# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""!Retain the last live map→optical pose for MQTT when SLAM stops."""

from __future__ import annotations

import logging
from enum import StrEnum

import numpy as np

log = logging.getLogger(__name__)


class PoseSource(StrEnum):
    LIVE = "live"
    HELD = "held"
    NONE = "none"


class PoseHold:
    """!Cache the most recent live pose and reuse it when SLAM pose is unavailable."""

    def __init__(self):
        self._last: np.ndarray | None = None
        self._held_logged = False
        self._missing_logged = False

    def reset(self) -> None:
        self._last = None
        self._held_logged = False
        self._missing_logged = False

    def resolve(
        self,
        live: np.ndarray | None,
        *,
        hold: bool = True,
    ) -> tuple[np.ndarray | None, PoseSource]:
        """!Return pose for MQTT extrinsics and how it was chosen.

        @param live  Fresh map→optical from SLAM/TF, or None when unavailable.
        @param hold  When True, reuse the last live pose after SLAM stops.
        """
        if live is not None:
            self._last = np.asarray(live, dtype=np.float64).copy()
            self._held_logged = False
            self._missing_logged = False
            return self._last, PoseSource.LIVE

        if hold and self._last is not None:
            if not self._held_logged:
                log.info(
                    "Detection: reusing last camera pose for MQTT extrinsics "
                    "(SLAM/localization unavailable)"
                )
                self._held_logged = True
            return self._last, PoseSource.HELD

        if not self._missing_logged:
            log.warning(
                "Detection: no camera pose for MQTT extrinsics — publish without extrinsics "
                "until SLAM provides a pose"
            )
            self._missing_logged = True
        return None, PoseSource.NONE
