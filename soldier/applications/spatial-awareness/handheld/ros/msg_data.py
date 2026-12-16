# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Views of ROS message payloads without an extra ``bytes()`` copy."""

from __future__ import annotations

import numpy as np


def as_numpy_uint8(data) -> np.ndarray:
    """!Return a uint8 view of *data* when the buffer protocol allows it.

    ``bytes(msg.data)`` copies array.array / memoryview payloads.  Callers that
    keep the result past a ROS callback still need ``.copy()`` / ``astype``.
    """
    if isinstance(data, np.ndarray):
        if data.dtype == np.uint8:
            return np.ascontiguousarray(data).reshape(-1)
        return np.ascontiguousarray(data).view(np.uint8).reshape(-1)
    try:
        return np.frombuffer(data, dtype=np.uint8)
    except (TypeError, ValueError, BufferError):
        return np.frombuffer(bytes(data), dtype=np.uint8)
