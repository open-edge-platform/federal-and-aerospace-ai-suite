# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import time

from app.metrics import normalize
from conftest import metrics_payload


def test_normalize_units_and_overall():
    snap = normalize(metrics_payload())
    assert snap["cpu"] == {
        "user": 12.5,
        "system": 3.5,
        "idle": 84.0,
        "overall": 16.0,
        "freq_mhz": 3100.0,
        "temp_c": 55.0,
        "power_w": 21.0,
    }
    assert snap["gpu"]["overall"] == 70.0 and snap["gpu"]["overall_method"] == "max_engine"
    assert snap["gpu"]["engines"] == {"ccs": 70.0}
    assert snap["gpu"]["freq_mhz"] == 2050 and snap["gpu"]["power_w"] == 9.5
    assert snap["memory"]["used_gb"] == 8.0 and snap["memory"]["total_gb"] == 32.0
    assert snap["memory"]["bandwidth_gbps"] is None and snap["na"]["memory.bandwidth_gbps"] == "not_reported"


def test_npu_sentinel_and_missing_series():
    snap = normalize(metrics_payload())
    assert snap["npu"]["utilization"] == 0.0
    assert snap["npu"]["power_w"] is None and snap["na"]["npu.power_w"] == "unavailable"
    assert snap["na"]["npu.temp_c"] == "not_reported"


def test_stale_and_unreachable():
    old = normalize(metrics_payload(now=time.time() - 60))
    assert old["cpu"]["user"] is None and old["na"]["cpu.user"] == "stale"
    down = normalize(None)
    assert down["na"] == {"all": "no_data"} and down["gpu"]["overall"] is None


def test_powerstat_preferred_over_gpu_plugin_package():
    ts = int(time.time() * 1e9)
    extra = {
        "p": {
            "name": "powerstat_package_current_power_consumption_watts",
            "tags": {"package_id": "0"},
            "fields": {"value": 14.25},
            "timestamp": ts,
        }
    }
    assert normalize(metrics_payload(**extra))["cpu"]["power_w"] == 14.2
