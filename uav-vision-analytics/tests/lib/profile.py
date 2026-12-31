# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The test profile (UAV_TEST_PROFILE, or `make ... PROFILE=`): which optional features a run tests.

auto   what the host has: captions when the captioning model is exported, video search when the ground station runs
       with it (make up-vss); the e2e journey uses its own defaults (captions auto, ground station basic).
light  no captions and the ground station without video search, for a small machine: caption tests skip, and the
       e2e journey deploys neither.
full   everything: a caption test fails when the captioning model is missing and a search test fails when video search
       is off; the e2e journey deploys captions and video search.

GPU, NPU and camera tests follow the hardware in every profile. A variable set explicitly wins over the profile.
"""

import os

import pytest

NAMES = ("auto", "light", "full")
NAME = os.environ.get("UAV_TEST_PROFILE", "").strip().lower() or "auto"

# the settings each profile gives the e2e script (CAPTIONING_CHOICE, GROUND_STATION_CHOICE) and the ground-station checks
SETTINGS = {
    "auto": {},
    "light": {"CAPTIONING_CHOICE": "off", "GROUND_STATION_CHOICE": "basic"},
    "full": {"CAPTIONING_CHOICE": "auto", "GROUND_STATION_CHOICE": "vss", "UAV_TEST_GS_MODE": "vss"},
}


def apply() -> None:
    """Put the profile's settings into the environment, below any variable already set."""
    if NAME not in NAMES:
        raise pytest.UsageError(f"UAV_TEST_PROFILE={NAME!r}: use one of {', '.join(NAMES)}")
    for key, value in SETTINGS[NAME].items():
        os.environ.setdefault(key, value)


def captions_unavailable(reason: str) -> None:
    """End a caption test that cannot run: skipped, or failed when the full profile requires captions."""
    if NAME == "full":
        pytest.fail(f"UAV_TEST_PROFILE=full requires captions: {reason}")
    pytest.skip(reason)
