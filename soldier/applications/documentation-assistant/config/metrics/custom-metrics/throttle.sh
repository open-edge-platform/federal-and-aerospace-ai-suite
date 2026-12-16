#!/bin/sh
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# Thermal throttle counters (cumulative since boot): package count (first package)
# and the maximum core count. Rising values during a benchmark mean the device
# throttled (to be correlated with K-xx latency on the target device).
base=/sys/devices/system/cpu
pkg=$(cat "$base"/cpu0/thermal_throttle/package_throttle_count 2>/dev/null) || exit 0
core_max=0
for f in "$base"/cpu[0-9]*/thermal_throttle/core_throttle_count; do
    [ -r "$f" ] || continue
    v=$(cat "$f")
    [ "$v" -gt "$core_max" ] && core_max=$v
done
echo "thermal_throttle package_count=${pkg}i,core_count_max=${core_max}i"
